"""Staging-only comparison using the published dashboard ledger.
compute_excess_and_shortfall_offsets below is copied unchanged from the
source notebook; runtime assertions verify the published month-end balances,
shortfalls and costs before showing experimental results.
"""
import pandas as pd
import numpy as np
import joblib

def compute_excess_and_shortfall_offsets(df):
    # First-pass columns
    df['First_Pass_Excess_Credits_Cumulative'] = 0.0
    df['First_Pass_Immediate_Shortfall_Offset'] = 0.0
    df['First_Pass_End_Of_Month_Shortfall_Offset'] = 0.0
    df['First_Pass_Excess_Used_To_Offset_PriorShortfalls'] = 0.0
    df['First_Pass_Excess_Credits_Cumulative_Before_Offset'] = 0.0
    df['First_Pass_Excess_Credits_Cumulative_After_Offset'] = 0.0
    df['First_Pass_Remaining_Shortfall'] = 0.0
    df['First_Pass_Month_End_Excess_Credits_Cumulative'] = 0.0

    # Second-pass columns
    df['Second_Pass_Excess_Cumulative_Final_Before_Adjustment'] = 0.0
    df['Second_Pass_Excess_Cumulative_Final'] = 0.0
    df['Second_Pass_End_Of_Month_Shortfall_Offset'] = 0.0
    df['Second_Pass_Final_Remaining_Shortfall'] = 0.0
    df['Second_Pass_Month_End_Excess_Credits_Cumulative_Final'] = 0.0

    cumulative_excess = 0
    previous_month_excess = 0  # Track excess from previous billing month

    unique_billing_months = df[['Billing_Month_Start', 'Billing_Month_End']].drop_duplicates()
    for i, (month_start, month_end) in unique_billing_months.iterrows():
        month_df = df[(df['Billing_Month_Start'] == month_start) & (df['Billing_Month_End'] == month_end)]

        for idx in month_df.index:
            row = df.loc[idx]
            excess = row['Unified_Hourly_Excess_Credits']
            shortfall = row['Unified_Hourly_Shortfall']

            # If new billing year (May start), reset excess to 0
            if row['date_timestamp'].month == 4 and row['date_timestamp'].day == 1 and row['date_timestamp'].hour == 0:
                previous_month_excess = 0

            # Carry forward previous month's final excess before any shortfall subtraction
            if idx == month_df.index[0]:
                if i > 0:
                    cumulative_excess = previous_month_excess  # Start directly from previous excess
                else:
                    cumulative_excess = 0  # First billing month starts fresh

            cumulative_excess += excess  # Add new excess credits
            df.at[idx, 'First_Pass_Excess_Credits_Cumulative_Before_Offset'] = cumulative_excess

            # Apply immediate offset
            if shortfall > 0 and cumulative_excess > 0:
                offset_amount = min(shortfall, cumulative_excess)
                df.at[idx, 'First_Pass_Immediate_Shortfall_Offset'] = offset_amount
                cumulative_excess -= offset_amount
                df.at[idx, 'First_Pass_Excess_Used_To_Offset_PriorShortfalls'] += offset_amount
                df.at[idx, 'First_Pass_Remaining_Shortfall'] = shortfall - offset_amount
            else:
                df.at[idx, 'First_Pass_Remaining_Shortfall'] = shortfall

            df.at[idx, 'First_Pass_Excess_Credits_Cumulative'] = cumulative_excess
            df.at[idx, 'First_Pass_Excess_Credits_Cumulative_After_Offset'] = cumulative_excess

            # Store month-end cumulative excess credits
            if row['date_timestamp'] == month_end:
                df.at[idx, 'First_Pass_Month_End_Excess_Credits_Cumulative'] = cumulative_excess
                df.at[idx, 'Second_Pass_Month_End_Excess_Credits_Cumulative_Final'] = cumulative_excess  # Placeholder, will be updated after second pass

        # Second pass: Use final month-end excess to offset shortfalls progressively
        month_end_excess_final = df.at[month_df.index[-1], 'Second_Pass_Month_End_Excess_Credits_Cumulative_Final']

        for idx in month_df.index:
            if idx == month_df.index[0]:
                df.at[idx, 'Second_Pass_Excess_Cumulative_Final_Before_Adjustment'] = month_end_excess_final

            previous_excess = df.at[idx - 1, 'Second_Pass_Excess_Cumulative_Final'] if idx > month_df.index[0] else month_end_excess_final
            df.at[idx, 'Second_Pass_Excess_Cumulative_Final_Before_Adjustment'] = previous_excess

            if df.at[idx, 'First_Pass_Remaining_Shortfall'] > 0 and previous_excess > 0:
                end_of_month_offset = min(df.at[idx, 'First_Pass_Remaining_Shortfall'], previous_excess)
                df.at[idx, 'Second_Pass_End_Of_Month_Shortfall_Offset'] = end_of_month_offset
                df.at[idx, 'Second_Pass_Final_Remaining_Shortfall'] = df.at[idx, 'First_Pass_Remaining_Shortfall'] - end_of_month_offset
                previous_excess -= end_of_month_offset
            else:
                # If no excess was available, keep the First Pass remaining shortfall
                df.at[idx, 'Second_Pass_Final_Remaining_Shortfall'] = df.at[idx, 'First_Pass_Remaining_Shortfall']

            df.at[idx, 'Second_Pass_Excess_Cumulative_Final'] = previous_excess

        # Ensure the last row's Second_Pass_Month_End_Excess_Credits_Cumulative_Final matches Second_Pass_Excess_Cumulative_Final
        df.at[month_df.index[-1], 'Second_Pass_Month_End_Excess_Credits_Cumulative_Final'] = df.at[month_df.index[-1], 'Second_Pass_Excess_Cumulative_Final']

        # Carry forward the final excess for the next month, but only after second pass
        previous_month_excess = round(df.at[month_df.index[-1], 'Second_Pass_Excess_Cumulative_Final'], 2)

    return df

def run_case(df, modeled, cutoff, mode):
    frame=df.copy().reset_index(drop=True)
    asof=frame.date_timestamp.gt(cutoff)
    if mode == 'forecast':
        c=np.where(asof, frame.Estimated_Consumption.abs(), frame.Consumption.abs())
    else:
        c=frame.Consumption.abs().to_numpy()
    if modeled is None:
        p=np.where(asof, frame.Estimated_Production, frame.Production) if mode=='forecast' else frame.Production.to_numpy()
    else:
        p=np.where(asof, modeled, frame.Production)
    frame['Unified_Hourly_Excess_Credits']=np.maximum(p-c,0)
    frame['Unified_Hourly_Shortfall']=np.where(c>0,np.maximum(c-p,0),0)
    frame=compute_excess_and_shortfall_offsets(frame)
    frame['payout']=frame.Second_Pass_Final_Remaining_Shortfall*frame.Unified_Cost_Per_KWh
    result=frame.groupby('Billing_Month_End').agg(
        bank=('Second_Pass_Month_End_Excess_Credits_Cumulative_Final','last'),
        shortfall=('Second_Pass_Final_Remaining_Shortfall','sum'),payout=('payout','sum'))
    return result

def rows(csv, year):
    names=['date_timestamp','Solaredge_Update_Date','Billing_Year','Billing_Month_Start','Billing_Month_End',
           'Consumption','Estimated_Consumption','Production','Estimated_Production','predicted_value',
           'Unified_Cost_Per_KWh','Second_Pass_Month_End_Excess_Credits_Cumulative_Final',
           'Remaining_Shortfall','Row_Level_Payout','is_daylight','day_of_month','solar_angle',
           'solar_azimuth','global_tilted_irradiance','solar_day_count','Estimated_Area_Solar_Production']
    d=pd.read_csv(csv,usecols=names)
    d=d[d.Billing_Year<=year].copy()
    for c in ['date_timestamp','Solaredge_Update_Date','Billing_Month_Start','Billing_Month_End']:
        d[c]=pd.to_datetime(d[c],format='mixed')
    d=d.sort_values('date_timestamp').reset_index(drop=True)
    if d.date_timestamp.duplicated().any() or len(d)==0:
        raise ValueError('Empty billing year or duplicate local timestamps')
    return d

def cand(d, model):
    x=d.assign(month=d.date_timestamp.dt.month,hour=d.date_timestamp.dt.hour)
    return np.where(d.is_daylight.eq(0),0,model.predict(x[list(model.feature_names_in_)]))

def check_reference(d, ref):
    pub=d.groupby('Billing_Month_End').agg(bank=('Second_Pass_Month_End_Excess_Credits_Cumulative_Final','last'),
        shortfall=('Remaining_Shortfall','sum'),payout=('Row_Level_Payout','sum'))
    np.testing.assert_allclose(ref.to_numpy(),pub.to_numpy(),rtol=0,atol=1e-6)

def main(csv, model_file):
    model=joblib.load(model_file)
    real=rows(csv,2026)
    cutoff=real.Solaredge_Update_Date.max()
    old=run_case(real,None,cutoff,'forecast')
    check_reference(real,old)
    new=run_case(real,cand(real,model),cutoff,'forecast')
    print('Forecast cutoff:', cutoff)
    pd.testing.assert_frame_equal(old.loc[old.index<=cutoff],new.loc[new.index<=cutoff])
    print(pd.concat({'current':old,'challenger':new},axis=1).loc[old.index>cutoff].round(2).to_string())
    print('Forecast total:',old.loc[old.index>cutoff,['shortfall','payout']].sum().round(2).to_dict(),
          new.loc[new.index>cutoff,['shortfall','payout']].sum().round(2).to_dict())

    h=rows(csv,2025)
    hcut=pd.Timestamp('2026-01-01 23:00:00')
    actual=run_case(h,None,hcut,'historical')
    check_reference(h,actual)
    legacy=run_case(h,h.predicted_value.to_numpy(),hcut,'historical')
    candidate=run_case(h,cand(h,model),hcut,'historical')
    historic=pd.concat({'actual':actual,'current':legacy,'challenger':candidate},axis=1).loc[actual.index>hcut]
    print('Historical, measured consumption for both:',hcut)
    print(historic.round(2).to_string())
    print('Historical bank MAE:',(legacy.bank-actual.bank).loc[actual.index>hcut].abs().mean(),
          (candidate.bank-actual.bank).loc[actual.index>hcut].abs().mean())

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description='Staging-only side-by-side credit ledger')
    p.add_argument('csv')
    p.add_argument('candidate_model',help='Trusted candidate generated locally by the retraining script')
    a=p.parse_args()
    main(a.csv,a.candidate_model)
